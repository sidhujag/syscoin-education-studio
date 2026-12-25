"""Read retained public receipts without replaying provider actions or archive scans."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from studio import org_public as public, org_store as store
from tests import seeded_roster


NOW = 1_800_000_000
N = 4000
INDEXES = {"org_public_post_priority", "org_public_post_recent",
           "org_public_attempt_recent", "org_public_attempt_unsettled"}


def indexes(db):
    return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='index'")} & INDEXES


def seed(db):
    # Explicit historical records only. No central provider or live account.
    for stmt in public.SCHEMA:
        db.execute(stmt)
    db.execute("""INSERT INTO org_public_accounts(provider,revision,account_id,handle,subreddit,member_id,custodian,
        purpose,writable,fee,state,connected,checked,next_at,cursor)
        VALUES('x',1,'fixture','Education','','marketing','Sample','public guides',1,0,'ready',?,?,?,0)""",
        (NOW-1000,NOW-60,NOW+60))
    def posts(rows):
        db.executemany("""INSERT INTO org_public_posts(id,provider,account_id,revision,author,reviewer,stage,source,
            title,text,copy,digest,state,created,grant_id,grant_revision,remote,url,sent)
            VALUES(?,'x','fixture',1,'marketing','coordinator','guide','https://syscoin.org/learn',
            'Education guide','Reviewed guide','Example published',?,?,?,1,1,?,?,?)""",
            ((i,f"fixture-{i}",state,created,f"native-{i}" if state=="sent" else "",
              f"https://example.invalid/{i}" if state=="sent" else "",created if state=="sent" else None)
             for i,state,created in rows))
    posts([(10000+i,"unknown" if i==0 else "sent",NOW-i*600) for i in range(17)])
    posts([(i,"sent",NOW-store.DAY*180-i*3600) for i in range(1,N+1)])
    db.executemany("""INSERT INTO org_public_samples(post,at,counters)
        VALUES(?,?,?)""",((10000+i,NOW-j*100,'{"views":10}') for i in range(2,16) for j in range(2)))
    db.executemany("""INSERT INTO org_public_attempts(provider,account_id,revision,job,operation,claim,epoch,
        started,status,ended,fee) VALUES('x','fixture',1,?,'sample',?,1,?,'sent',?,0)""",
        ((i,i,NOW-store.DAY*180-i*3600,NOW-store.DAY*180-i*3600+10) for i in range(1,N+1)))


class Checks:
    def read(self):
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            ticks=[]
            db.set_progress_handler(lambda: ticks.append(1) or 0,100)
            try:
                result=public.view(db,NOW)
            finally:
                db.set_progress_handler(None,0)
            return result,len(ticks),indexes(db)

    def test_retained_read_is_exact_after_first_writer_upgrade(self):
        with store.database(self.path,write=True) as db:
            seed(db)
            for name in INDEXES:
                db.execute(f"DROP INDEX IF EXISTS {name}")
        old, old_work, old_indexes = self.read()
        self.assertFalse(old_indexes)
        self.assertEqual([row["id"] for row in old["posts"]], [10000, *range(10016,10001,-1)])
        self.assertEqual(old["posts"][1]["measurement"]["state"],"missing")
        self.assertEqual(old["accounts"][0]["outcomes"]["accepted"],16)

        # A read-only frozen image still returns the same history. Only the
        # normal writer/open upgrade may install indexes.
        self.assertEqual(self.read()[0],old)
        self.reopen_writer()
        new, new_work, new_indexes = self.read()
        self.assertEqual(new,old)
        self.assertLess(new_work*8,old_work)
        self.assertEqual(new_indexes,INDEXES)

    def test_optional_schema_and_rollback(self):
        with store.database(self.path) as db:
            self.assertFalse(public.installed(db))
            self.assertFalse(indexes(db))
        with store.database(self.path,write=True) as db:
            seed(db)
            self.assertEqual(indexes(db),INDEXES)
            for name in INDEXES:
                db.execute(f"DROP INDEX {name}")
        with self.assertRaisesRegex(RuntimeError,"cancel the edit"):
            with store.database(self.path,write=True) as db:
                public.upgrade(db)
                self.assertEqual(indexes(db),INDEXES)
                raise RuntimeError("cancel the edit")
        self.assertFalse(self.read()[2])


class SQLiteArchive(Checks, TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))/"workspace"
        seeded_roster.init(self.path,NOW)

    def reopen_writer(self):
        seeded_roster.init(self.path,NOW)


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL.")
class PostgresArchive(Checks, TestCase):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        self.pool=self.enterContext(pg_pool())
        self.path=self.cold()

    def cold(self):
        from studio import pg_workspace
        with seeded_roster.workspace():
            return pg_workspace.Workspace(self.pool,None)

    def reopen_writer(self):
        self.path=self.cold()
        with store.database(self.path,write=True):
            pass
        self.path=self.cold()
