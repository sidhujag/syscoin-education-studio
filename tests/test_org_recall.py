"""Shared knowledge lookup and historical recall withdrawal, offline deterministic index."""
import os
import struct
from unittest import TestCase
from unittest.mock import patch

from studio import org_knowledge, org_semantic, org_store as store
from tests import historical_workspace_fixture as scripted


ACTOR, PEER = "auxpow", "protocol-research"


class SampleEncoder:
    """Treat two sample terms as synonyms without loading a system model."""
    tag = "local-fixture"

    def encode(self, texts, *, query=False):
        def sample(text):
            related = any(word in text.casefold() for word in ("amethyst", "crystalline"))
            return self.tag, struct.pack("ff", related, not related).ljust(1536,b"\0")
        return [sample(text) for text in texts]


class RecallTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,STUDIO_PGVECTOR="1"))
        self.f = scripted.History()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def restart(self):
        previous=self.f.path
        self.f.restart()
        previous.pool.close()

    def team_lesson(self):
        # A match is needed to bring this lesson back beyond the two most recent.
        with store.database(self.f.path, write=True) as db:
            manager = store.member(db, "protocol")
            key = store.remember(db, self.f.now, "protocol", "team", manager, "lesson",
                                 "Legend", "Amethyst means draft.", "Team review")
            for title in ("Borders", "Spacing"):
                store.remember(db, self.f.now, "protocol", "team", manager, "lesson",
                               title, "Compare two layouts.", "Team review")
        return key


    def test_current_scoped_shared_lookup_retrieves_by_meaning_after_restart(self):
        f = self.f
        key = self.team_lesson()
        self.restart()
        index = org_semantic.Index(SampleEncoder())
        self.assertGreater(index.update(f.path, limit=250), 0)
        with store.database(f.path) as db:
            query = "Compare crystalline colors."
            vector = index.query(query)
            for member in ("protocol", ACTOR, PEER,"marketing"):
                who=store.member(db,member)
                notes=org_knowledge.search(db,query,sector=who["sector"],member_id=member,
                    group_ids=store.ancestors(db,who),vector=vector)
                self.assertEqual(key in {note["id"] for note in notes},member!="marketing")

    def test_historical_recall_traces_are_withdrawn_with_their_exact_source(self):
        f=self.f
        key=self.team_lesson()
        with store.database(f.path,write=True) as db:
            other=store.remember(db,f.now,"protocol","team",store.member(db,"protocol"),
                "lesson","Other","Unrelated reference.","Team review")
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES(?,1,?,?,'fixture','completed')""",(ACTOR,f.now,f.now+60)).lastrowid
            for pos,ref in enumerate((key,other)):
                db.execute("INSERT INTO org_recalled VALUES(?,'note',?,1,?,?)",(ACTOR,ref,f.now,turn))
                db.execute("INSERT INTO org_latest_recall VALUES(?,?,'note',?,'full','fixture','prior')",(ACTOR,pos,ref))
        self.restart()
        with store.database(f.path,write=True) as db:
            org_knowledge.withdraw(db,key,now=f.now+1)
        with store.database(f.path) as db:
            for table in ("org_recalled","org_latest_recall"):
                self.assertEqual([row[0] for row in db.execute(f"SELECT ref FROM {table}")],[other])
            self.assertIsNotNone(db.execute("SELECT withdrawn_at FROM org_notes WHERE id=?",(key,)).fetchone()[0])


class PostgresRecallTests(RecallTests):
    def setUp(self):
        super().setUp()
        self.restart()
