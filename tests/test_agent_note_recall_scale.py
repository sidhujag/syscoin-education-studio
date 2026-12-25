"""Explicit own-note recall projects only its requested, stable top matches."""
from contextlib import contextmanager
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio.agent import Agent
from studio import agent_store


class RecallSelection(TestCase):
    def exercise(self, postgres):
        root = Path(self.enterContext(TemporaryDirectory()))
        if postgres:
            from studio.agent_postgres import Postgres
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            def path(name):
                return Postgres(pool,name,os.urandom(32))
        else:
            def path(name):
                return root/name
        agent = Agent.create(path("notes"),"Recall review")
        ids = [agent.remember(text) for text in (
            "Compiler and maple.", "Café compiler.",
            "Rare zircon evidence.", "Cafe compiler source.",
            "Maple compiler source.", "Compiler review maple source.",
            "Rare zircon note. Café compiler.", "Compiler review maple source.")]

        def expected(keys):
            with agent.store() as db:
                rows = {row["id"]:dict(row) for row in db.execute(
                    "SELECT * FROM memories WHERE id IN (SELECT value FROM json_each(?))",
                    (agent_store.encode(keys),))}
            return [rows[key] for key in keys]

        default = [ids[i] for i in (7,5,4,0,6,3)]
        self.assertEqual(agent_store.encode(agent.recall("compiler maple")),agent_store.encode(expected(default)))
        agent.preferences(recall=3)
        self.assertEqual(agent_store.encode(agent.recall("compiler maple")),agent_store.encode(expected(default[:3])))

        # The supported portable reader also accepts earlier saved preference
        # records. An unusual negative slice must not become an empty heap.
        with agent.store(write=True) as db:
            db.execute("UPDATE person SET preferences=?",(agent_store.encode({"recall":-1}),))
        archive = root/"older.json"
        agent.export(archive)
        restored = Agent.restore(path("restored"),archive)
        self.assertEqual(restored.recall("zircon"),expected([ids[6]]))
        agent.preferences(recall=6)

        with agent.store(write=True) as db:
            sample = db.execute("SELECT provenance,created FROM memories WHERE id=?",(ids[0],)).fetchone()
            # Actual retained remembered note shapes, many equal scores and
            # overlapping Unicode terms. Insertion order, not a clock tie,
            # defines the existing newest-first secondary order.
            db.executemany("INSERT INTO memories VALUES(?,?,?,?)",(
                (f"retained-{i}",f"Compiler review {i}. "+
                 ("Café maple source." if i%5==0 else "Review maple." if i%3==0 else "Source review."),
                 sample["provenance"],sample["created"]-i//10) for i in range(12000)))

        def measured(query, keys):
            before = expected(keys)
            counts = dict(rows=0,projected=0)
            # A mapping's keys() is called to project dict(row), independently
            # of Python heap timing or RSS. All original rows are still scored.
            class Row:
                def __init__(self,row):
                    self.row = row
                    counts["rows"] += 1
                def __getitem__(self,key):
                    return self.row[key]
                def keys(self):
                    counts["projected"] += 1
                    return self.row.keys()

            class Counted:
                def __init__(self,db):
                    self.db = db
                def __getattr__(self,name):
                    return getattr(self.db,name)
                def execute(self,sql,*args):
                    cursor = self.db.execute(sql,*args)
                    if sql == "SELECT * FROM memories ORDER BY rowid DESC":
                        return (Row(row) for row in cursor)
                    return cursor

            original = agent.store
            @contextmanager
            def counted(*,write=False):
                self.assertFalse(write)
                with original() as db:
                    changes = db.total_changes
                    version = db.execute("PRAGMA schema_version").fetchone()[0]
                    yield Counted(db)
                    self.assertEqual(db.total_changes,changes)
                    self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],version)
            with patch.object(agent,"store",counted):
                result = agent.recall(query)
            self.assertEqual(agent_store.encode(result),agent_store.encode(before))
            self.assertEqual(counts["rows"],12008)
            self.assertEqual(counts["projected"],len(keys))

        measured("compiler",[f"retained-{i}" for i in range(11999,11993,-1)])
        measured("COMPILER café maple",[f"retained-{i}" for i in range(11995,11969,-5)])
        measured("zircon",[ids[6],ids[2]])
        measured("unrelated",[])
        measured("the and",[])
        agent.preferences(recall=3)
        measured("compiler cafe maple",[f"retained-{i}" for i in (11995,11990,11985)])

    def test_local_note_selection_only_projects_requested_matches(self):
        self.exercise(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_local_note_selection_only_projects_requested_matches_postgres(self):
        self.exercise(True)
