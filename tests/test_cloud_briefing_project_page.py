"""Owner briefing pages transfer only the project rows needed by the visible page."""
import re
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_briefing, org_projects, org_store as store, org_work
from tests import seeded_roster
from tests.native_signed_checks import assert_read_only
from tests.native_pg_metrics import measure_reads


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


    def test_project_pages_resolve_only_selected_attachment_kinds(self):
        now = 1800000000
        path = seeded_roster.init(self, now)
        with store.database(path, write=True) as db:
            manager = store.member(db, "protocol")
            spec = dict(kind="brief", title="Current brief", body="Synthetic local work.",
                        revision_of=0, code="", fixture="")
            attached = org_work.save(db, now, manager, org_work.prepare(spec, {}), [])
            current = [org_projects.apply(db, manager, now+i, dict(action="create", id=0,
                title=f"Current project {i}", body="Compare the sample.", status=status,
                lead_id="auxpow"), attached if i==0 else None)
                for i,status in enumerate(("active","active","blocked","proposed","paused"))]

        def check(pages, *, bounded=True):
            revision = path.revision()
            with store.database(path) as db:
                self.assertTrue(db.repeatable_snapshot)
                # Independent full-archive oracle: exact metadata and attachment
                # kind, followed by the established priority/timestamp/ID order.
                expected = [dict(row) for row in db.execute("""SELECT p.id,p.title,p.lead_id,
                    p.status,p.updated_at,p.last_update AS revision,p.work_id,
                    CASE WHEN w.kind='storyboard' THEN w.id END AS storyboard
                    FROM org_projects p LEFT JOIN org_work w ON w.id=p.work_id""")]
                expected.sort(key=lambda r:(r["status"]!="blocked",r["status"] in ("done","paused"),
                                            -r["updated_at"],-r["id"]))
                def scans(plan):
                    yield plan
                    for item in plan.get("Plans", ()):
                        yield from scans(item)
                blocks = []
                for page in pages:
                    with measure_reads() as work:
                        cards, more = cloud_briefing._projects(db, now+20, page)
                    assert_read_only(work.statements)
                    self.assertEqual(len(work.plans), 1)
                    offset = (page-1)*60
                    self.assertEqual(cards, expected[offset:offset+60])
                    self.assertEqual(more, len(expected)>offset+60)
                    calls = sum(p["Actual Loops"] for p in scans(work.plans[0])
                                if p.get("Relation Name")=="org_work")
                    selected = min(61,max(0,len(expected)-offset))
                    if bounded:
                        self.assertLessEqual(calls, selected, page)
                        self.assertEqual(bool(calls), bool(selected), page)
                    blocks.append(work.blocks)
            self.assertEqual(path.revision(), revision)
            return blocks

        check((1,2), bounded=False)
        with store.database(path, write=True) as db:
            # Fictional retained archive with valid native foreign keys, mixed
            # attachment kinds, tied timestamps and all current priority classes.
            db.execute("""WITH work AS (
                INSERT INTO org_work(member_id,version,created_at,kind,title,body,sources)
                SELECT 'auxpow',1,i,CASE WHEN i%3=0 THEN 'storyboard' ELSE 'brief' END,
                    'Retained work '||i,'Prepared example.','[]' FROM generate_series(1,12000) i
                RETURNING id,created_at)
                INSERT INTO org_projects(proposer_id,manager_id,lead_id,title,body,status,
                                         created_at,updated_at,work_id)
                SELECT 'protocol','protocol','auxpow','Completed build '||w.created_at,'Prepared example.',
                    CASE WHEN w.created_at%100=0 THEN 'blocked' WHEN w.created_at%10=0 THEN 'active'
                         WHEN w.created_at%7=0 THEN 'paused' ELSE 'done' END,
                    w.created_at,w.created_at/2,CASE WHEN w.created_at%4=0 THEN NULL ELSE w.id END FROM work w""")
            db.execute("UPDATE org_work SET root=id WHERE root IS NULL")
            db.execute("ANALYZE org_work")
            db.execute("ANALYZE org_projects")
        pages = (1,100,2,20,201,202)
        dense = check(pages)
        for page, blocks in zip(pages,dense):
            self.assertLessEqual(blocks, dense[0]+300, page)
        print("Briefing selected attachments native blocks",dict(zip(pages,dense)), flush=True)
        with store.database(path, write=True) as db:
            org_projects.apply(db,store.member(db,"protocol"),now+10,dict(action="update",id=current[1],
                title="",body="Current blocker.",status="blocked",lead_id=""))
        check((1,2,201,202))
