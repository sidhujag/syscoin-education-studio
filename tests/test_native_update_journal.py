"""Real PostgreSQL transaction-local invalidation capture; no shared-image adapter."""
import json
from unittest import TestCase

from studio import org_updates
from tests.pg_fixture import pg_pool


def _tables(db):
    # Minimal typed relations for the trigger contract itself; full current
    # recipient projection is exercised by test_org_updates on native Workspace.
    extra = {"arrivals": {"sponsor":"TEXT", "batch":"TEXT", "identity":"TEXT", "serial":"BIGINT"},
             "peer_entries": {"kind":"TEXT", "audience":"TEXT", "details":"TEXT"},
             "people_channels": {"group_id":"BIGINT"}}
    texts = {"person","member_id","ref","batch","name","actor"}
    numbers = {"revision","resolved","active","enabled","staffing","blocked","revoked"}
    db.execute("CREATE TABLE org_minds(id TEXT)")
    for table, (key, fields) in org_updates._WATCH.items():
        columns = {key: "TEXT" if key in texts or table=="members" else "BIGINT"}
        columns.update({field:"BIGINT" if field in numbers else "TEXT" for field in fields.split()})
        columns.update(extra.get(table,{}))
        db.execute(f"CREATE TABLE org_{table}("+",".join(f"{k} {v}" for k,v in columns.items())+")")


def _rows(db):
    return [(source,ref,json.loads(prior) if prior and prior.startswith("[") else prior)
            for source,ref,prior in db.execute(
                "SELECT source,ref,prior FROM pg_temp.studio_changes ORDER BY seq")]


class Journal(TestCase):
    def test_typed_first_old_meaningful_changes_and_transaction_lifecycle(self):
        with pg_pool() as pool:
            with pool.connection() as db:
                _tables(db)
                org_updates.install(db)
                # Fresh initialization outside the logical writer cannot
                # create any journal records or require a temporary table.
                db.execute("INSERT INTO org_members VALUES('1',1,'original','research','lead','staff','Agent')")
                db.execute("INSERT INTO org_minds VALUES('1')")
                db.execute("INSERT INTO org_arrivals(id,state,member,sponsor,batch,identity,serial) VALUES(9,'placed','1','','b','key',0)")
                db.execute("INSERT INTO org_control(id,enabled,goal,staffing) VALUES(1,1,'Old goal',0)")
                db.execute("""INSERT INTO org_peer_entries VALUES
                    (3,'checked','contribution','studio','{"format":"tool"}'),
                    (4,'checked','contribution','studio','{"format":"method"}')""")
                db.execute("INSERT INTO org_grants VALUES(5,'paused',1),(6,'active',1)")
                db.execute("INSERT INTO org_arrival_appearance VALUES(7,'draft')")
                db.execute("INSERT INTO org_peer_claims VALUES(3)")
                db.execute("INSERT INTO org_people_channels VALUES('human',2)")
                db.execute("INSERT INTO org_team_plan VALUES('Research')")
                org_updates.watch(db)
                db.execute("UPDATE org_members SET parent_id=parent_id")
                db.execute("UPDATE org_arrivals SET serial=1")
                db.execute("UPDATE org_members SET parent_id='middle' WHERE id='1'")
                with db.transaction(force_rollback=True):
                    db.execute("UPDATE org_members SET parent_id='rolledback' WHERE id='1'")
                    db.execute("INSERT INTO org_chat_log VALUES(99)")
                db.execute("UPDATE org_members SET parent_id='final' WHERE id='1'")
                db.execute("INSERT INTO org_chat_log VALUES(1)")
                db.execute("UPDATE org_control SET goal='New goal'")
                db.execute("UPDATE org_control SET staffing=1")
                db.execute("UPDATE org_control SET staffing=staffing")
                db.execute("UPDATE org_peer_entries SET state=state")
                db.execute("UPDATE org_grants SET status='revoked' WHERE id=5")
                db.execute("UPDATE org_grants SET status='paused' WHERE id=6")
                db.execute("UPDATE org_arrival_appearance SET state='review' WHERE applicant=7")
                db.execute("UPDATE org_arrival_appearance SET state='active' WHERE applicant=7")
                db.execute("INSERT INTO org_arrival_appearance VALUES(8,'draft'),(9,'active')")
                db.execute("UPDATE org_arrivals SET state='left' WHERE id=9")
                db.execute("DELETE FROM org_peer_claims WHERE entry=3")
                db.execute("DELETE FROM org_people_channels WHERE person='human'")
                db.execute("DELETE FROM org_team_plan WHERE name='Research'")
                expected = [
                    ("members","1",["original",1,"Agent","lead","staff","research",1]),
                    ("members","1",["middle",1,"Agent","lead","staff","research",1]),
                    ("chat_log",1,None),("control",None,None),("control","staffing",None),
                    ("peer_entries",3,"checked"),("grants",6,None),
                    ("arrival_appearance",7,None),("arrival_appearance",9,None),
                    ("arrivals",9,["1","placed","","b","key"]),
                    ("peer_claims",3,None),("people_channels","human",None),("team_plan","Research",None)]
                self.assertEqual(_rows(db),expected)
                org_updates.stop(db)
                db.execute("INSERT INTO org_chat_log VALUES(19)")
                self.assertEqual(_rows(db),expected)
                org_updates.watch(db)
                self.assertEqual(_rows(db),[])
                db.execute("INSERT INTO org_chat_log VALUES(20)")
                self.assertEqual(_rows(db),[("chat_log",20,None)])
                org_updates.stop(db)
            # Reuse this pool's same available connection: commit empties
            # the temp journal and transaction-local activation.
            with pool.connection() as db:
                self.assertEqual(_rows(db),[])
                self.assertNotEqual(db.execute("SELECT current_setting('studio.watch',true)").fetchone()[0],"on")
                with db.transaction(force_rollback=True):
                    org_updates.watch(db)
                    db.execute("INSERT INTO org_chat_log VALUES(21)")
                    self.assertEqual(_rows(db),[("chat_log",21,None)])
                self.assertEqual(_rows(db),[])
                self.assertNotEqual(db.execute("SELECT current_setting('studio.watch',true)").fetchone()[0],"on")
                self.assertEqual(db.execute("SELECT count(*) FROM org_chat_log WHERE event_id=21").fetchone()[0],0)
                self.assertIsNone(db.execute("""SELECT 1 FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                    WHERE n.nspname=current_schema() AND c.relname='studio_changes'""").fetchone())
