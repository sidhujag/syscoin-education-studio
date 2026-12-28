"""Retained native archive reminder custody, never a central reminder scheduler."""
from unittest import TestCase

from studio import org_chat_cleanup, org_store as store
from tests.native_pg_fixture import native_workspace, reopen_workspace

NOW=1_800_000_000


class AgendaTests(TestCase):
    def test_restored_archive_keeps_exact_member_rows_without_scheduling(self):
        workspace=self.enterContext(native_workspace("demo",now=NOW))
        with store.database(workspace,write=True) as db:
            db.execute("UPDATE org_control SET enabled=0")
            staff=db.execute("SELECT id FROM org_members WHERE rank='staff' AND sector='engineering' ORDER BY ordinal LIMIT 1").fetchone()[0]
            reader=db.execute("SELECT id FROM org_members WHERE rank='staff' AND sector='community' ORDER BY ordinal LIMIT 1").fetchone()[0]
            plans={staff:"Compare the sample counters",reader:"Which label is clearer?","engineering":"Check the trial schedule"}
            archived=[dict(id=10+i,member_id=actor,title=title,due_at=NOW+3600,repeat_minutes=0)
                      for i,(actor,title) in enumerate(plans.items())]
            # One already retained entry must not be replaced by an earlier
            # archived copy or rebound to a different actor.
            db.execute("""INSERT INTO org_agenda(id,member_id,title,due_at,repeat_minutes)
                VALUES(12,'engineering',%s,%s,0)""",("Current retained reminder",NOW+7200))
            db.execute("INSERT INTO org_chat_trash VALUES(%s,%s,0,0,%s)",
                ("archive",NOW,store.compact(dict(messages=[],members=[],agenda=archived))))
            before=tuple(db.execute("SELECT id,next_at FROM org_minds ORDER BY id"))
        with self.assertRaises(InterruptedError),store.database(workspace,write=True) as db:
            self.assertEqual(org_chat_cleanup.move(db,NOW,dict(restore="archive")),{"restored":True})
            raise InterruptedError
        workspace=reopen_workspace(self,workspace)
        with store.database(workspace) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_agenda").fetchone()[0],1)
            self.assertTrue(db.execute("SELECT 1 FROM org_chat_trash WHERE id='archive'").fetchone())
        with store.database(workspace,write=True) as db:
            self.assertEqual(org_chat_cleanup.move(db,NOW,dict(restore="archive")),{"restored":True})
        with store.database(workspace) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            for actor,title in plans.items():
                row,=db.execute("SELECT title,due_at,repeat_minutes FROM org_agenda WHERE member_id=%s",(actor,))
                self.assertEqual(tuple(row),("Current retained reminder",NOW+7200,0)
                                 if actor=="engineering" else (title,NOW+3600,0))
                self.assertTrue(all(other not in row[0] for member,other in plans.items() if actor!=member))
            self.assertEqual(tuple(db.execute("SELECT id,next_at FROM org_minds ORDER BY id")),before)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_trash WHERE id='archive'").fetchone())
        with self.assertRaises(store.Conflict),store.database(workspace,write=True) as db:
            org_chat_cleanup.move(db,NOW,dict(restore="archive"))
