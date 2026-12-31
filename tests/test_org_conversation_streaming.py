"""Channel search transfers only the exact title batches it consumes."""
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from studio import org_conversations as rail


class _Result:
    def __init__(self, db, rows, streamed=False):
        self.db,self.rows,self.streamed=db,rows,streamed
        self.at=0

    def fetchmany(self, size):
        assert not self.streamed or self.db.open
        batch=self.rows[self.at:self.at+size]
        self.at+=len(batch)
        if self.streamed:
            self.db.received+=len(batch)
        return batch


class _Heads:
    """Model only the existing two PG cursor contracts, not SQL performance."""
    def __init__(self, count):
        # A large retained, currently visible authorized channel inventory.
        # Same normalized title prefix, distinct actual name and identity.
        self.rows=[dict(id=i,title=f"Straße · Café {i}",updated_at=1800000000,
                        last=0) for i in range(count,0,-1)]
        if count>=100:
            self.rows[-2]["title"]="Unique latest rare example"
        self.open=False
        self.received=0
        self.queries=[]
        self.streams=0

    @staticmethod
    def key(row):
        return row["updated_at"],row["last"]==0,row["last"] or row["id"]

    def selected(self, query, args):
        assert query.startswith("WITH heads AS (")
        assert "NOT EXISTS (SELECT 1 FROM org_closed_chats z WHERE z.id=h.id)" in query
        assert "a.action IN ('archived','restored')" in query
        assert "ORDER BY updated_at DESC,(last=0) DESC,coalesce(nullif(last,0),id) DESC" in query
        rows=self.rows
        if "eligible AS MATERIALIZED" in query:
            rows=[r for r in rows if self.key(r)<args[:3]]
            args=args[3:]
        if " LIMIT %s" in query:
            rows=rows[:args[0]]
        return rows

    def execute(self,query,args=()):
        assert not self.open, "Close the searched title cursor before the next read."
        self.queries.append(query)
        if not query.startswith("WITH heads AS ("):
            assert query.lstrip().startswith("SELECT m.id FROM org_members")
            return [("engineering",)]
        rows=self.selected(query,args)
        self.received+=len(rows)  # unnamed cursor receives complete SQL result
        return _Result(self,rows)

    @contextmanager
    def stream(self,query,args=()):
        assert not self.open
        self.open=True
        self.streams+=1
        self.queries.append(query)
        try:
            yield _Result(self,self.selected(query,args),True)
        finally:
            self.open=False


class StreamedTitleSearch(TestCase):
    def setUp(self):
        self.enterContext(patch.object(rail.org_discussions,"indexed",return_value=True))

    def test_broad_search_only_receives_a_page_of_titles(self):
        for count in (1000,12000):
            with self.subTest(count=count):
                db=_Heads(count)
                first=rail.page(db,search="STRASSE · cafe\u0301")
                self.assertEqual([x["id"] for x in first["channels"]],list(range(count,count-48,-1)))
                self.assertEqual(first["recent"],["engineering"])
                self.assertFalse(db.open)
                self.assertEqual(db.received,49)
                self.assertEqual(db.streams,1)
                db.received=0
                next_page=rail.page(db,before=first["before"],search=" Straße · Café ")
                self.assertEqual([x["id"] for x in next_page["channels"]],list(range(count-48,count-96,-1)))
                self.assertEqual(db.received,49)
                self.assertFalse(db.open)

    def test_plain_rare_and_empty_search_keep_exact_contract(self):
        db=_Heads(1000)
        plain=rail.page(db)
        self.assertEqual(len(plain["channels"]),48)
        self.assertEqual(db.received,49)
        self.assertEqual(db.streams,0)
        db.received=0
        rare=rail.page(db,search="rare example")
        self.assertEqual([r["id"] for r in rare["channels"]],[2])
        self.assertIsNone(rare["before"])
        self.assertEqual(db.received,1000)
        db.received=0
        empty=rail.page(db,search="not present")
        self.assertEqual(empty,dict(channels=[],before=None,recent=["engineering"]))
        self.assertEqual(db.received,1000)
        self.assertFalse(db.open)
        db.received=0
        for before,search in ((plain["before"],"other"),("invalid","Straße"),(None,"x"*129)):
            with self.assertRaises(ValueError):
                rail.page(db,before=before,search=search)
        self.assertEqual(db.received,0)
        self.assertFalse(db.open)

    def test_close_early_even_without_page_wrapper(self):
        db=_Heads(1000)
        rows=rail._rooms(db,None)
        self.assertEqual(next(rows)["id"],1000)
        self.assertTrue(db.open)
        rows.close()
        self.assertFalse(db.open)
        self.assertEqual(db.received,49)

    def test_generator_closes_if_title_projection_raises(self):
        db=_Heads(1000)
        original=rail._fold
        def fold(value):
            if value.startswith("Straße"):
                raise RuntimeError("synthetic title projection interruption")
            return original(value)
        with patch.object(rail,"_fold",side_effect=fold):
            with self.assertRaisesRegex(RuntimeError,"projection interruption"):
                rail.page(db,search="strasse")
        self.assertFalse(db.open)
        self.assertEqual(db.received,49)
