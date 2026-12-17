"""Source lookup outlives both the summary cache and previous deployments."""
from unittest import TestCase

from studio import org_continuity as history, org_dialogue_index as index, org_store as store
from tests import test_org_continuity as fixtures


class PrivateIndex(TestCase):
    def setUp(self):
        case=self.case=fixtures.PrivateContinuity()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.db=case.db

    def bury(self,n=62):
        for i in range(n):
            self.case.now+=3600
            self.case.dm(f"Remember that the June workshop {i} starts on Wednesday.")

    def old(self):
        self.db.execute("DROP TABLE org_private_dialogue")
        self.db.execute("DROP TABLE org_dialogue_terms")
        self.db.commit()

    def test_read_only_upgrade_and_first_write_keep_the_latest_short_correction(self):
        c=self.case
        self.bury(15)
        head=c.dm("The Redwood cap is 0.250 SYS.")
        key=head
        for n in range(12):
            self.bury(3)
            key=c.dm(f"Use 0.{249-n} SYS instead.",reply=key)
        self.bury()
        query="What is the current Redwood cap?"
        def current(db):
            items,stamp=history.context(db,fixtures.MEMBER,c.now,query)
            self.assertEqual(items[0]["text"],"Use 0.238 SYS instead.")
            self.assertTrue(history.current(db,stamp,c.now))
            pair,_=history.lookup(db,fixtures.MEMBER,c.now,f"@dialogue:dm:{head}")
            self.assertEqual([r["ref"] for r in pair],[f"dm:{key}",f"dm:{head}"])
            self.assertEqual(pair[-1]["kind"],"historical")
            return items[0]
        expected=current(self.db)
        self.old()
        with store.database(c.path) as db:
            db.execute("PRAGMA query_only=ON")
            self.assertEqual(current(db),expected)
            self.assertEqual(db.total_changes,0)
        c.dm("Could you read the outline?")
        self.assertEqual(current(self.db),expected)

    def test_intervening_quotes_do_not_hide_the_only_amendment(self):
        c=self.case
        head=c.dm("The Willow cap is 0.250 SYS.")
        c.dm("Is the cap still right?",reply=head)
        key=c.dm("Use 0.180 SYS instead.",reply=head)
        for i in range(12):
            c.dm(f"Is draft {i} ready?",reply=head)
        self.bury()
        self.old()
        self.assertEqual(c.find(f"dm:{head}")[0][0]["ref"],f"dm:{key}")

    def test_historical_years_dont_bury_the_live_amount(self):
        c=self.case
        first=c.dm("The Birch cap is 0.250 SYS.")
        answer=c.dm("The Birch cap is 0.180 SYS.")
        for i in range(10):
            c.dm(f"The Birch cap was 2.25 SYS in {2010+i}.")
        self.bury()
        rows,stamp=c.read("What is the current Birch cap?")
        self.assertEqual(rows[0]["ref"],f"dm:{answer}")
        self.assertTrue(history.current(self.db,stamp,c.now))
        self.assertEqual(c.find(f"dm:{first}")[0][0]["ref"],f"dm:{answer}")

    def test_spoken_and_written_amendments_after_eviction_and_rollback(self):
        c=self.case
        self.bury(15)
        head=c.say("The Kestrel budget is 1.99 SYS.")
        self.bury()
        first,stamp=c.read("What is the Kestrel budget now?")
        self.assertEqual(first[0]["ref"],f"voice:{head}")
        self.db.execute("SAVEPOINT retry")
        c.dm("The Kestrel budget is 1.09 SYS.")
        self.assertFalse(history.current(self.db,stamp,c.now))
        self.db.execute("ROLLBACK TO retry")
        self.assertTrue(history.current(self.db,stamp,c.now))
        key=c.dm("The Kestrel budget is 0.19 SYS.")
        self.bury()
        self.assertEqual(c.find("Kestrel")[0][0]["ref"],f"dm:{key}")
        self.assertEqual(c.find(f"voice:{head}")[0][0]["ref"],f"dm:{key}")
        self.old()
        self.assertTrue(index.prepare(self.db,fixtures.MEMBER))
        self.assertFalse(index.prepare(self.db,fixtures.MEMBER))
        self.assertEqual(c.find("Kestrel")[0][0]["ref"],f"dm:{key}")

    def test_index_is_neither_original_text_nor_visibility_authority(self):
        c=self.case
        self.bury(16)
        c.dm("El prototipo de Orquídea se presentará en Ávila con Inés.")
        other=c.dm("La revisión de Orquídea será en Lima.",actor="marketing")
        other_voice=c.say("The workshop for Orquídea is tomorrow.",meet=True)
        self.bury()
        tag=index._tag(fixtures.MEMBER,"t:orquidea")
        self.db.executemany("INSERT INTO org_dialogue_terms VALUES(?,?)",[(tag,other),(tag,-other_voice)])
        got=c.find("Orquidea")[0]
        self.assertEqual([item["text"] for item in got],
                         ["El prototipo de Orquídea se presentará en Ávila con Inés."])
        self.assertFalse(c.find(f"dm:{other}")[0])
        self.assertFalse(c.find(f"voice:{other_voice}")[0])
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_dialogue_terms WHERE "
                         "typeof(tag)!='blob' OR length(tag)!=12 OR typeof(source)!='integer'").fetchone()[0],0)

    def test_common_words_do_not_force_a_scan_or_one_query_per_reference(self):
        c=self.case
        self.bury(100)
        def cost():
            sql=[]
            steps=[]
            self.db.set_trace_callback(sql.append)
            self.db.set_progress_handler(lambda:steps.append(1),100)
            try:
                items,_=c.read("Which workshop is in June?")
            finally:
                self.db.set_trace_callback(None)
                self.db.set_progress_handler(None,0)
            self.assertTrue(items)
            self.assertLessEqual(len(store.compact(items).encode()),1400)
            self.assertLess(sum("FROM org_dialogue_terms" in q for q in sql),15)
            return len(steps)
        before=cost()
        self.bury(900)
        self.assertLess(cost(),before*2)
