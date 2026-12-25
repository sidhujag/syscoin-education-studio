"""Real loopback PostgreSQL and synthetic agent data. No shared Studio state."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from os import environ, urandom
from threading import Barrier, Event, current_thread
from time import monotonic, sleep
from unittest import TestCase, skipUnless
from unittest.mock import patch
import sqlite3

from studio.agent_postgres import Postgres, StoreError
from studio import agent_postgres as storage


@skipUnless(environ.get("STUDIO_TEST_PG_URL"), "Use an isolated loopback PostgreSQL server")
class PersonalStore(TestCase):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        self.pool = self.enterContext(pg_pool())
        self.key = urandom(32)
        self.store = Postgres(self.pool, "sample", self.key)

    def worker(self, slot="sample", *, key=None):
        from studio.pg_store import Pool
        with self.pool.connection() as pg:
            schema = pg.execute("SELECT current_schema()").fetchone()[0]
        pool = Pool(self.pool.fixture_dsn, schema=schema)
        self.addCleanup(pool.close)
        return Postgres(pool, slot, self.key if key is None else key)

    def create(self, store=None, label="sample", size=0):
        with (store or self.store).transaction(write=True, create=True) as db:
            db.execute("CREATE TABLE person(id INTEGER PRIMARY KEY, name TEXT, edits INTEGER)")
            db.execute("INSERT INTO person VALUES(1,?,0)", (label,))
            db.execute("CREATE TABLE data(id INTEGER REFERENCES person(id), payload BLOB)")
            if size:
                db.execute("INSERT INTO data VALUES(1,zeroblob(?))", (size,))

    def read(self, store=None):
        with (store or self.store).transaction() as db:
            return tuple(db.execute("SELECT name,edits FROM person").fetchone())

    def state(self):
        with self.pool.connection() as pg:
            heads=pg.execute("SELECT * FROM agent_snapshots ORDER BY slot").fetchall()
            blocks=pg.execute("SELECT * FROM agent_snapshot_blocks ORDER BY slot,ordinal").fetchall()
        return heads,blocks

    def test_missing_create_collision_blank_database_and_restart(self):
        with self.assertRaises(FileNotFoundError):
            self.read()
        with self.assertRaises(FileNotFoundError), self.store.transaction(write=True):
            self.fail("Missing agent must not open a workspace")
        with self.assertRaises(ValueError), self.store.transaction(create=True):
            self.fail("Invalid mode")
        blank=Postgres(self.pool,"blank",self.key)
        with blank.transaction(write=True,create=True) as db:
            self.assertEqual(list(db.execute("SELECT name FROM sqlite_schema")),[])
        with self.worker("blank").transaction() as db:
            self.assertEqual(list(db.execute("SELECT name FROM sqlite_schema")),[])
        with self.assertRaises(FileNotFoundError):
            self.read()
        self.create()
        with self.assertRaises(FileExistsError):
            self.create(self.worker())
        self.assertEqual(self.read(self.worker()), ("sample",0))
        with self.pool.connection() as pg:
            self.assertIsNone(pg.execute("SELECT to_regclass('studio_workspace')").fetchone()[0])

    def test_sqlite_contract_and_read_only_snapshot(self):
        self.create()
        with self.store.transaction() as db:
            self.assertIs(db.row_factory,sqlite3.Row)
            self.assertTrue(db.in_transaction)
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0],1)
            self.assertEqual(db.execute("PRAGMA temp_store").fetchone()[0],2)
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0],"memory")
            self.assertEqual(db.execute("PRAGMA database_list").fetchone()[2],"")
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0],1)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("UPDATE person SET edits=1")
            self.assertFalse(getattr(self.pool.local,"connection",None))
            with self.store.transaction(write=True) as other:
                self.assertIsNot(db,other)
                other.execute("UPDATE person SET edits=2")
            self.assertEqual(db.execute("SELECT edits FROM person").fetchone()["edits"],0)
        with self.assertRaises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")
        with self.assertRaises(sqlite3.IntegrityError), self.store.transaction(write=True) as db:
            db.execute("INSERT INTO data VALUES(99,X'AB')")
        self.assertEqual(self.read(),("sample",2))

    def test_42_independent_agents_overlapping_first_boot_and_fresh_pool(self):
        slots=[f"agent-{i:02d}" for i in range(42)]
        stores=[Postgres(self.pool,s,self.key) for s in slots]
        gate=Barrier(5,timeout=8)
        def init(i):
            if i<5:
                gate.wait()
            self.create(stores[i],f"private record for {slots[i]}")
            with stores[i].transaction(write=True) as db:
                db.execute("UPDATE person SET edits=?", (i+1,))
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(init,range(42)))
        with self.pool.connection() as pg:
            schema=pg.execute("SELECT current_schema()").fetchone()[0]
            tables={s[0] for s in pg.execute("SELECT tablename FROM pg_tables WHERE schemaname=%s",(schema,))}
            self.assertEqual(tables,{"agent_snapshots","agent_snapshot_blocks"})
        from studio.pg_store import Pool
        other=Pool(self.pool.fixture_dsn,schema=schema)
        self.addCleanup(other.close)
        for i,s in enumerate(slots):
            self.assertEqual(self.read(Postgres(other,s,self.key)),(f"private record for {s}",i+1))
        heads,blocks=self.state()
        self.assertEqual((len(heads),len({row[0] for row in blocks})),(42,42))
        self.assertEqual({r[2] for r in heads},{2})
        for row in heads+blocks:
            for field in row:
                if isinstance(field,bytes):
                    self.assertFalse(any(token in field for token in
                        (b"private record for",b"CREATE TABLE",b"SQLite format 3",self.key,b"agent-00")))

    def overlap_install(self, action, *, partial=False):
        """Commit the first slot while another backend is checking the schema."""
        def second_worker():
            with self.pool.connection() as pg:
                if partial:
                    # Both tables still look absent. Wait for the real DDL lock.
                    return action(pg)
                execute = pg.execute
                first = []
                def pause_between_lookups(query, *args, **kwargs):
                    blocks = "to_regclass('agent_snapshot_blocks')"
                    if not first and blocks in query:
                        # Keep both native lookups in the same SELECT. Let the
                        # initializer commit just before the second lookup.
                        pause = "pg_advisory_xact_lock(hashtext(current_schema()), 7)"
                        query = query.replace(blocks, f"(CASE WHEN {pause} IS NOT NULL THEN {blocks} END)")
                        cursor = execute(query, *args, **kwargs)
                        first.append(cursor.fetchone())
                        cursor.scroll(0, mode="absolute")
                        return cursor
                    return execute(query, *args, **kwargs)
                with patch.object(pg, "execute", pause_between_lookups):
                    result = action(pg)
                self.assertEqual(first, [(False, True)])
                return result

        with ThreadPoolExecutor(max_workers=1) as executor:
            with self.pool.connection() as pg, pg.transaction():
                self.create()
                if partial:
                    pg.execute("DROP TABLE agent_snapshot_blocks")
                else:
                    pg.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()), 7)")
                waiting = executor.submit(second_worker)
                deadline = monotonic() + 8
                while not pg.execute("""SELECT EXISTS (SELECT 1 FROM pg_locks
                        WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))""").fetchone()[0]:
                    if waiting.done():
                        waiting.result()
                        self.fail("The second worker did not wait for the first")
                    self.assertLess(monotonic(), deadline)
                    sleep(0.005)
            return waiting.result(timeout=8)

    def test_create_during_schema_commit(self):
        second = Postgres(self.pool, "second", self.key)
        self.overlap_install(lambda pg: self.create(second, "next"))
        self.assertEqual(self.read(self.worker()), ("sample", 0))
        self.assertEqual(self.read(self.worker("second")), ("next", 0))

    def test_read_during_schema_commit(self):
        self.assertEqual(self.overlap_install(lambda pg: self.read()), ("sample", 0))

    def test_partial_schema_committed_while_waiting_is_not_repaired(self):
        second = Postgres(self.pool, "second", self.key)
        with self.assertRaisesRegex(StoreError, "could not be verified"):
            self.overlap_install(lambda pg: self.create(second), partial=True)
        with self.pool.connection() as pg:
            self.assertIsNone(pg.execute("SELECT to_regclass('agent_snapshot_blocks')").fetchone()[0])
            self.assertEqual(pg.execute("SELECT count(*) FROM agent_snapshots").fetchone()[0], 1)

    def test_persistent_partial_schema_blocks_read_and_create(self):
        self.create()
        second = Postgres(self.pool, "second", self.key)
        for table in ("agent_snapshots", "agent_snapshot_blocks"):
            with self.subTest(table=table), self.pool.connection() as pg, pg.transaction(force_rollback=True):
                pg.execute(f"ALTER TABLE {table} RENAME TO missing")
                with self.assertRaisesRegex(StoreError, "could not be verified"):
                    self.read()
                with self.assertRaisesRegex(StoreError, "could not be verified"):
                    self.create(second)
        self.assertEqual(self.read(), ("sample", 0))

    def test_same_slot_create_has_one_winner(self):
        gate=Barrier(4,timeout=8)
        def run(i):
            gate.wait()
            try:
                self.create(Postgres(self.pool,"sample",self.key),label=str(i))
            except FileExistsError:
                return None
            return str(i)
        with ThreadPoolExecutor(max_workers=4) as pool:
            winners=[s for s in pool.map(run,range(4)) if s is not None]
        self.assertEqual(winners,[self.read(self.worker())[0]])

    def test_overlapping_writers_serialize_per_slot(self):
        self.create()
        workers=[self.store,self.worker(),self.worker()]
        barrier=Barrier(3,timeout=8)
        def increment(worker):
            barrier.wait()
            values=[]
            for _ in range(6):
                with worker.transaction(write=True) as db:
                    prior=db.execute("SELECT edits FROM person").fetchone()[0]
                    values.append(prior)
                    db.execute("UPDATE person SET edits=?",(prior+1,))
            return values
        with ThreadPoolExecutor(max_workers=3) as pool:
            results=list(pool.map(increment,workers))
        self.assertEqual(sorted(v for values in results for v in values),list(range(18)))
        self.assertEqual(self.read(),("sample",18))
        self.assertEqual(self.state()[0][0][2],19)

    def test_writer_never_publishes_partial_data_or_blocks_other_slot(self):
        self.create()
        other=Postgres(self.pool,"independent",self.key)
        self.create(other,label="other")
        waiting=Event()
        def update(other):
            if other is self.store:
                waiting.set()
            with other.transaction(write=True) as db:
                db.execute("UPDATE person SET edits=edits+1")
        with ThreadPoolExecutor(max_workers=2) as pool:
            with self.assertRaisesRegex(RuntimeError,"abort"), self.store.transaction(write=True) as db:
                db.execute("UPDATE person SET edits=17")
                blocked=pool.submit(update,self.store)
                self.assertTrue(waiting.wait(4))
                pool.submit(update,other).result(timeout=5)
                self.assertFalse(blocked.done())
                raise RuntimeError("abort")
            blocked.result(timeout=5)
        self.assertEqual(self.read(),("sample",1))
        self.assertEqual(self.read(other),("other",1))

    def test_failed_initialization_and_sqlite_commit_remain_rollbackable(self):
        with self.assertRaisesRegex(ValueError,"bad data"), self.store.transaction(write=True,create=True) as db:
            db.execute("CREATE TABLE partial(x)")
            db.commit()
            raise ValueError("bad data")
        with self.assertRaises(FileNotFoundError):
            self.read()
        self.create()
        prior=self.state()
        with self.assertRaisesRegex(ValueError,"abort"),self.store.transaction(write=True) as db:
            db.execute("UPDATE person SET name='must never appear'")
            db.commit()
            raise ValueError("abort")
        self.assertEqual(prior,self.state())
        self.assertEqual(self.read(self.worker()),("sample",0))

    def test_changed_blocks_only_noop_write_shrink_and_multi_batch(self):
        n=storage._BLOCK*(storage._BATCH+2)+111
        self.create(size=n)
        previous,blocks=self.state()
        self.assertGreater(len(blocks),storage._BATCH)
        self.assertTrue(all(len(b[3])<=storage._BLOCK+storage._OVERHEAD for b in blocks))
        with self.store.transaction(write=True) as db:
            self.assertEqual(db.execute("SELECT length(payload) FROM data").fetchone()[0],n)
        self.assertEqual((previous,blocks),self.state())
        with self.worker().transaction(write=True) as db:
            db.execute("UPDATE person SET edits=1")
        heads,edited=self.state()
        self.assertEqual((previous[0][2],heads[0][2]),(1,2))
        self.assertNotEqual(previous[0][4],heads[0][4])
        changed=[i for i,(before,after) in enumerate(zip(blocks,edited)) if before!=after]
        self.assertTrue(changed)
        self.assertLess(len(changed),len(blocks))
        self.assertEqual(changed,[b[1] for b in edited if b[2]==2])
        self.assertEqual(self.read(),("sample",1))
        with self.store.transaction(write=True) as db:
            db.execute("DELETE FROM data")
        current,smaller=self.state()
        self.assertLess(len(smaller),len(edited))
        self.assertEqual(current[0][3],sum(len(row[3])-storage._OVERHEAD for row in smaller))
        with self.worker().transaction() as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertEqual(list(db.execute("SELECT * FROM data")),[])

    def test_changed_block_comparison_matches_original_cold_and_warm_growth(self):
        for warm in (False,True):
            with self.subTest(warm=warm):
                writer=Postgres(self.pool,f"comparison-{warm}",self.key,
                    cache_bytes=4*1024*1024 if warm else 0)
                self.create(writer,size=storage._BLOCK*3+111)
                def snapshot():
                    heads,blocks=self.state()
                    return next(h for h in heads if h[0]==writer._slot),{
                        b[1]:b for b in blocks if b[0]==writer._slot}
                original=writer._save
                for sql,args in (
                    ("UPDATE person SET edits=1",()),
                    ("UPDATE data SET payload=zeroblob(?)",(storage._BLOCK*9+321,)),
                    ("DELETE FROM data",()),
                    ("UPDATE person SET edits=1",()),
                ):
                    prior_head,prior_blocks=snapshot()
                    observed=[]
                    def save(pg,prior,image):
                        _,old,versions=prior
                        self.assertIsInstance(old,bytes if warm else bytearray)
                        # Reproduce the previous exact memoryview comparison
                        # across every original, grown, shrunk and final block.
                        before=memoryview(old)
                        changed={pos//storage._BLOCK for pos in range(0,len(image),storage._BLOCK)
                                 if before[pos:pos+storage._BLOCK]!=image[pos:pos+storage._BLOCK]}
                        observed.append((changed,len(image)))
                        return original(pg,prior,image)
                    with patch.object(writer,"_save",side_effect=save):
                        with writer.transaction(write=True) as db:
                            db.execute(sql,args)
                    changed,size=observed[0]
                    head,blocks=snapshot()
                    self.assertEqual(head[3],size)
                    self.assertEqual(head[2],prior_head[2]+bool(changed))
                    self.assertEqual(set(blocks),set(range((size+storage._BLOCK-1)//storage._BLOCK)))
                    for pos,block in blocks.items():
                        if pos in changed:
                            self.assertEqual(block[2],head[2])
                        else:
                            self.assertEqual(block,prior_blocks[pos])
                    if not changed:
                        self.assertEqual((head,blocks),(prior_head,prior_blocks))
                before=snapshot()
                with self.assertRaisesRegex(ValueError,"rollback"),writer.transaction(write=True) as db:
                    db.execute("UPDATE person SET edits=99")
                    raise ValueError("rollback")
                self.assertEqual(snapshot(),before)
                self.assertEqual(self.read(writer),("sample",1))
                with writer.transaction() as db:
                    self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
                    self.assertEqual(list(db.execute("SELECT * FROM data")),[])

    def test_interrupted_block_writes_roll_back_header_and_every_changed_block(self):
        class Stopped(BaseException):
            pass
        self.create()
        prior=self.state()
        seal=self.store._seal
        count=0
        def interrupted(data,aad):
            nonlocal count
            if aad.startswith(b"page"):
                count+=1
                if count>storage._BATCH:
                    raise Stopped()
            return seal(data,aad)
        with patch.object(self.store,"_seal",interrupted):
            with self.assertRaises(Stopped), self.store.transaction(write=True) as db:
                db.execute("UPDATE person SET edits=10")
                db.execute("INSERT INTO data VALUES(1,zeroblob(?))",(storage._BLOCK*(storage._BATCH+2),))
        self.assertEqual(count,storage._BATCH+1)
        self.assertEqual(self.state(),prior)
        self.assertEqual(self.read(self.worker()),("sample",0))

    def test_wrong_root_copy_and_invalid_inputs_never_replace_the_store(self):
        self.create()
        previous=self.state()
        wrong=self.worker(key=urandom(32))
        for write in (False,True):
            with self.subTest(write=write),self.assertRaises(StoreError),wrong.transaction(write=write):
                self.fail("Unverified data reached SQLite")
        with self.assertRaises(FileExistsError):
            self.create(wrong)
        for slot,key in (("",self.key),("x"*101,self.key),("a/b",self.key),(".bad",self.key),
                         ("é",self.key),("x",b"short"),("x","d"*32),("x",None)):
            with self.assertRaises(ValueError):
                Postgres(self.pool,slot,key)
        self.assertEqual(previous,self.state())

    def test_modified_header_body_swapped_position_missing_extra_and_old_blocks(self):
        self.create(size=storage._BLOCK*3+100)
        old=self.state()[1][0]
        with self.store.transaction(write=True) as db:
            db.execute("UPDATE person SET edits=2")
        previous=self.state()
        count=len(previous[1])
        changes=[
            ("unknown format","UPDATE agent_snapshots SET format=format+1",()),
            ("modified generation","UPDATE agent_snapshots SET revision=revision+1",()),
            ("unverified size","UPDATE agent_snapshots SET size=size+4096",()),
            ("seal","UPDATE agent_snapshots SET seal=set_byte(seal,0,get_byte(seal,0)#1)",()),
            ("tampered ciphertext","UPDATE agent_snapshot_blocks SET payload=set_byte(payload,36,get_byte(payload,36)#1) WHERE ordinal=1",()),
            ("swap","UPDATE agent_snapshot_blocks a SET payload=(SELECT payload FROM agent_snapshot_blocks WHERE ordinal=2) WHERE a.ordinal=1",()),
            ("missing","DELETE FROM agent_snapshot_blocks WHERE ordinal=1",()),
            ("extra","INSERT INTO agent_snapshot_blocks SELECT slot,%s,revision,payload FROM agent_snapshot_blocks WHERE ordinal=0",(count,)),
            ("unbound generation","UPDATE agent_snapshot_blocks SET revision=2 WHERE ordinal=1",()),
            ("older authenticated block","UPDATE agent_snapshot_blocks SET revision=%s,payload=%s WHERE ordinal=0",old[2:]),
            ("truncated","UPDATE agent_snapshot_blocks SET payload=substring(payload FROM 2) WHERE ordinal=0",()),
            ("missing relation","DROP TABLE agent_snapshot_blocks",()),
        ]
        for label,query,args in changes:
            with self.subTest(label=label), self.pool.connection() as pg, pg.transaction(force_rollback=True):
                pg.execute(query,args)
                with patch.object(storage,"_memory",side_effect=AssertionError("Opened damaged snapshot")):
                    for write in (False,True):
                        with self.assertRaises(StoreError),self.store.transaction(write=write):
                            self.fail("Accepted a damaged agent")
        self.assertEqual(previous,self.state())
        self.assertEqual(self.read(),("sample",2))

    def test_final_block_batch_proves_no_extra_ordinal_on_cold_or_warm_load(self):
        # The last cold batch can be exactly full. A sparse excess row after
        # it must be rejected just as a surplus adjacent row is rejected.
        self.create(size=storage._BLOCK*(storage._BATCH-1))
        before=self.state()
        count=len(before[1])
        self.assertEqual(count,storage._BATCH)
        warm=Postgres(self.pool,"sample",self.key,cache_bytes=4*1024*1024)
        cold=Postgres(self.pool,"sample",self.key)
        for worker in (warm,cold):
            for label,query,args in (
                ("adjacent surplus","INSERT INTO agent_snapshot_blocks SELECT slot,%s,revision,payload FROM agent_snapshot_blocks WHERE ordinal=0",(count,)),
                ("sparse surplus","INSERT INTO agent_snapshot_blocks SELECT slot,%s,revision,payload FROM agent_snapshot_blocks WHERE ordinal=0",(count+16,)),
                ("missing final","DELETE FROM agent_snapshot_blocks WHERE ordinal=%s",(count-1,)),
                ("missing interior","DELETE FROM agent_snapshot_blocks WHERE ordinal=1",()),
                ("duplicate","INSERT INTO agent_snapshot_blocks SELECT slot,ordinal,revision,payload FROM agent_snapshot_blocks WHERE ordinal=0",()),
                ("modified ciphertext","UPDATE agent_snapshot_blocks SET payload=set_byte(payload,36,get_byte(payload,36)#1) WHERE ordinal=%s",(count-1,)),
                ("zero size","UPDATE agent_snapshots SET size=0",()),
            ):
                self.assertEqual(self.read(worker),("sample",0))
                with self.subTest(warm=worker is warm,label=label),self.pool.connection() as pg,pg.transaction(force_rollback=True):
                    if label=="duplicate":
                        # The persisted primary key already excludes duplicates.
                        from psycopg.errors import UniqueViolation
                        with self.assertRaises(UniqueViolation),pg.transaction():
                            pg.execute(query,args)
                        continue
                    if label=="zero size":
                        pg.execute("ALTER TABLE agent_snapshots DROP CONSTRAINT agent_snapshots_size_check")
                    pg.execute(query,args)
                    with patch.object(storage,"_memory",side_effect=AssertionError("Opened damaged snapshot")):
                        for write in (False,True):
                            with self.assertRaises(StoreError),worker.transaction(write=write):
                                self.fail("Accepted damaged snapshot")
                self.assertEqual(self.state(),before)
        # Good rows and exact block count still authenticate; unchanged reads
        # and a no-op write cannot change the encrypted manifest.
        with self.pool.connection() as pg:
            pg_class=type(pg)
        execute=pg_class.execute
        for worker in (warm,cold):
            self.assertEqual(self.read(worker),("sample",0))
            selected=[]
            def counted(pg,sql,*args,**kwargs):
                if "FROM agent_snapshot_blocks" in str(sql):
                    selected.append(sql)
                return execute(pg,sql,*args,**kwargs)
            with patch.object(pg_class,"execute",counted):
                self.assertEqual(self.read(worker),("sample",0))
            self.assertEqual(len(selected),1)
            with worker.transaction(write=True) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
        self.assertEqual(self.state(),before)

    def test_opt_in_cache_reuses_only_a_verified_block_and_detects_stale_metadata(self):
        self.create(size=storage._BLOCK*8+100)
        warm=Postgres(self.pool,"sample",self.key,cache_bytes=1024*1024)
        with patch.object(warm,"_open",wraps=warm._open) as opened:
            self.assertEqual(self.read(warm),("sample",0))
            cold=opened.call_count
            self.assertGreater(cold,8)
            opened.reset_mock()
            self.assertEqual(self.read(warm),("sample",0))
            self.assertEqual(opened.call_count,1)  # Header still authenticated.
            old_head=self.state()[0][0]
            with self.worker().transaction(write=True) as db:
                db.execute("UPDATE person SET edits=2")
            opened.reset_mock()
            self.assertEqual(self.read(warm),("sample",2))
            self.assertGreater(opened.call_count,1)
            self.assertLess(opened.call_count,cold)
        prior=self.state()
        for query,args in [
            ("UPDATE agent_snapshot_blocks SET payload=set_byte(payload,36,get_byte(payload,36)#1) WHERE ordinal=1",()),
            ("UPDATE agent_snapshots SET revision=%s,size=%s,seal=%s",old_head[2:]),
            ("DELETE FROM agent_snapshot_blocks WHERE ordinal=1",()),
            ("INSERT INTO agent_snapshot_blocks SELECT slot,%s,revision,payload FROM agent_snapshot_blocks WHERE ordinal=0",(len(prior[1]),)),
        ]:
            self.assertEqual(self.read(warm),("sample",2))
            with self.pool.connection() as pg, pg.transaction(force_rollback=True):
                pg.execute(query,args)
                with patch.object(storage,"_memory",side_effect=AssertionError("Opened damaged cached snapshot")):
                    with self.assertRaises(StoreError),warm.transaction(write=True):
                        self.fail("Opened damaged state")
                self.assertIsNone(warm._cache)
            self.assertEqual(self.state(),prior)
        self.assertEqual(self.read(warm),("sample",2))
        cold=Postgres(self.pool,"sample",self.key,cache_bytes=4096)
        self.assertEqual(self.read(cold),("sample",2))
        self.assertIsNone(cold._cache)

    def test_successful_write_replaces_cached_plaintext_before_idle(self):
        self.create(size=storage._BLOCK*8)
        warm=Postgres(self.pool,"sample",self.key,cache_bytes=1024*1024)
        with warm.transaction(write=True) as db:
            db.execute("UPDATE person SET edits=73")
        old=warm._cache[0]
        with warm.transaction(write=True) as db:
            db.execute("UPDATE person SET edits=92")
        self.assertNotEqual(warm._cache[0],old)
        with storage._memory(warm._cache[0],False) as db:
            self.assertEqual(db.execute("SELECT edits FROM person").fetchone()[0],92)
        with patch.object(warm,"_open",wraps=warm._open) as opened:
            self.assertEqual(self.read(warm),("sample",92))
            self.assertEqual(opened.call_count,1)

    def test_delayed_same_handle_postcommit_cannot_replace_newer_cache(self):
        self.create(size=storage._BLOCK*8)
        warm=Postgres(self.pool,"sample",self.key,cache_bytes=1024*1024)
        self.read(warm)
        committed,resume=Event(),Event()
        actual=warm._postgres

        @contextmanager
        def post_commit_delay():
            with actual() as pg:
                yield pg
            # PostgreSQL already released the header lock. Let a later writer
            # publish on the same handle before the old caller can publish.
            if current_thread().name.startswith("older"):
                committed.set()
                if not resume.wait(10):
                    raise AssertionError("Older writer timed out.")

        def write(value):
            with warm.transaction(write=True) as db:
                db.execute("UPDATE person SET edits=?",(value,))

        with patch.object(warm,"_postgres",post_commit_delay):
            with ThreadPoolExecutor(max_workers=1,thread_name_prefix="older") as executor:
                older=executor.submit(write,41)
                try:
                    self.assertTrue(committed.wait(10))
                    write(73)
                    with storage._memory(warm._cache[0],False) as db:
                        self.assertEqual(db.execute("SELECT edits FROM person").fetchone()[0],73)
                finally:
                    resume.set()
                older.result(timeout=10)
        with storage._memory(warm._cache[0],False) as db:
            self.assertEqual(db.execute("SELECT edits FROM person").fetchone()[0],73)
        with patch.object(warm,"_open",wraps=warm._open) as opened:
            self.assertEqual(self.read(warm),("sample",73))
            self.assertEqual(opened.call_count,1)

    def test_independent_warm_writers_serialize_and_cache_never_survives_error(self):
        self.create(size=storage._BLOCK*8)
        warm=Postgres(self.pool,"sample",self.key,cache_bytes=1024*1024)
        other=self.worker()
        other=Postgres(other._pool,"sample",self.key,cache_bytes=1024*1024)
        for store in (warm,other):
            self.assertEqual(self.read(store),("sample",0))
        gate=Barrier(2,timeout=8)
        def update(store,receipt):
            gate.wait()
            with store.transaction(write=True) as db:
                db.execute("CREATE TABLE IF NOT EXISTS receipts(id INTEGER PRIMARY KEY, position INTEGER)")
                db.execute("UPDATE person SET edits=edits+1")
                position=db.execute("SELECT edits FROM person").fetchone()[0]
                db.execute("INSERT INTO receipts VALUES(?,?)",(receipt,position))
        with ThreadPoolExecutor(max_workers=2) as threads:
            one=threads.submit(update,warm,1)
            two=threads.submit(update,other,2)
            one.result(); two.result()
        for store in (warm,other):
            self.assertEqual(self.read(store),("sample",2))
            with store.transaction() as db:
                self.assertEqual(sorted(r[0] for r in db.execute("SELECT position FROM receipts")),[1,2])
        with self.assertRaises(RuntimeError),warm.transaction(write=True) as db:
            db.execute("UPDATE person SET edits=99")
            raise RuntimeError("Rollback local operation")
        self.assertIsNone(warm._cache)
        self.assertEqual(self.read(warm),("sample",2))

    def test_warm_cache_cannot_follow_outer_rollback_or_lost_commit(self):
        import psycopg
        self.create(size=storage._BLOCK*8)
        warm=Postgres(self.pool,"sample",self.key,cache_bytes=1024*1024)
        self.assertEqual(self.read(warm),("sample",0))
        with self.pool.connection() as pg, pg.transaction(force_rollback=True):
            with warm.transaction(write=True) as db:
                db.execute("UPDATE person SET edits=3")
            self.assertEqual(self.read(warm),("sample",3))
        self.assertEqual(self.read(warm),("sample",0))

        real=self.pool
        class Lost:
            armed=False
            @contextmanager
            def connection(self):
                with real.connection() as pg:
                    yield pg
                if self.armed:
                    raise psycopg.OperationalError("Synthetic lost acknowledgement")
        fault=Lost()
        once=Postgres(fault,"sample",self.key,cache_bytes=1024*1024)
        self.assertEqual(self.read(once),("sample",0))
        self.assertIsNotNone(once._cache)
        fault.armed=True
        with self.assertRaises(StoreError),once.transaction(write=True) as db:
            db.execute("UPDATE person SET edits=1")
        self.assertIsNone(once._cache)
        self.assertEqual(self.read(warm),("sample",1))

    def test_different_slot_cannot_borrow_header_or_blocks(self):
        self.create()
        other=Postgres(self.pool,"second",self.key)
        self.create(other,label="independent")
        first,second=self.store._slot,other._slot
        for header in (False,True):
            with self.subTest(header=header), self.pool.connection() as pg, pg.transaction(force_rollback=True):
                pg.execute("""UPDATE agent_snapshot_blocks a SET payload=b.payload
                           FROM agent_snapshot_blocks b WHERE a.ordinal=b.ordinal
                           AND a.slot=%s AND b.slot=%s""",(first,second))
                if header:
                    pg.execute("""UPDATE agent_snapshots a SET seal=b.seal,size=b.size
                                  FROM agent_snapshots b WHERE a.slot=%s AND b.slot=%s""",(first,second))
                with self.assertRaises(StoreError):
                    self.read()
                self.assertEqual(self.read(other),("independent",0))

    def test_lost_commit_acknowledgment_is_uncertain_and_cannot_resubmit(self):
        import psycopg
        real=self.pool
        class Lost:
            @contextmanager
            def connection(self):
                with real.connection() as pg:
                    yield pg
                raise psycopg.OperationalError("opaque internal diagnostics")
        once=Postgres(Lost(),"sample",self.key)
        with self.assertRaises(StoreError) as exc:
            self.create(once)
        self.assertNotIn("opaque",str(exc.exception))
        self.assertIn("before retrying",str(exc.exception))
        self.assertEqual(self.read(self.worker()),("sample",0))
        with self.assertRaises(FileExistsError):
            self.create()

    def test_outer_transaction_can_rollback_and_nested_stale_writer_cannot_replace_successor(self):
        self.create()
        with self.pool.connection() as pg, pg.transaction(force_rollback=True):
            with self.store.transaction(write=True) as db:
                db.execute("UPDATE person SET edits=1")
            self.assertEqual(self.read(),("sample",1))
        self.assertEqual(self.read(self.worker()),("sample",0))
        with self.assertRaises(StoreError),self.store.transaction(write=True) as earlier:
            earlier.execute("UPDATE person SET edits=2")
            with self.store.transaction(write=True) as later:
                later.execute("UPDATE person SET edits=3")
        self.assertEqual(self.read(),("sample",0))

    def test_store_and_message_limits_fail_closed(self):
        self.create()
        before=self.state()
        with patch.object(storage,"_MAX",2*storage._BLOCK):
            for size in (storage._BLOCK+8192,storage._BLOCK*3):
                with self.subTest(size=size),self.assertRaisesRegex(StoreError,"storage limit"):
                    with self.store.transaction(write=True) as db:
                        db.execute("INSERT INTO data VALUES(1,zeroblob(?))",(size,))
        self.assertEqual(self.state(),before)
        with patch.object(storage,"_MAX",4096):
            with self.assertRaises(StoreError):
                self.read()
        self.assertEqual(self.read(),("sample",0))

    def test_no_attachment_or_disk_store(self):
        real=sqlite3.connect
        def connect(path,*args,**kwargs):
            self.assertEqual(path,":memory:")
            return real(path,*args,**kwargs)
        with patch.object(sqlite3,"connect",connect):
            self.create()
            with self.store.transaction(write=True) as db:
                self.assertEqual(db.getlimit(sqlite3.SQLITE_LIMIT_ATTACHED),0)
                with self.assertRaises(sqlite3.OperationalError):
                    db.execute("ATTACH DATABASE ':memory:' AS another")
            self.assertEqual(self.read(),("sample",0))
