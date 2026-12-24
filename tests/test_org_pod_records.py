"""Member-bound notes, using the real record checks and a disposable workspace."""
from unittest import TestCase
from unittest.mock import patch

from studio import org_private_notes, org_private_records as private, org_store as store
from tests import test_org_private_notes as fixture
from tests.test_org_private_notes import A, B, LABEL, LOGIN, NOW, OPAQUE, TEXT


class PodRecords(TestCase):
    def setUp(self):
        f=self.f=fixture.PrivateNotes()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.seed()
        self.db=f.db
        self.trusted=f.records
        f.records=self.notes=private.notes_for(self.trusted,A)

    def test_menu_never_opens_a_service_label_or_value(self):
        service=self.db.execute("SELECT label,value FROM org_private_records WHERE actor=? AND slot='login'",(A,)).fetchone()
        with patch.object(self.trusted,"_open",wraps=self.trusted._open) as opened:
            self.assertEqual(self.notes.count(self.db,A),1)
            self.assertEqual(self.notes.list(self.db,A),[dict(slot="note",revision=1,label=LABEL,kind="note")])
            self.assertIn("@private",self.f.offer())
            self.assertEqual(self.f.lookup("@private:label:Desk account")[0],[])
            self.assertEqual(self.f.lookup("@private:login:1")[0],[])
            self.assertFalse(any(call.args[1] in service for call in opened.call_args_list))
        self.assertEqual(self.trusted.count(self.db,A),2)
        self.assertIsNone(private.notes_for(None,A))

    def test_only_the_bound_actor_can_reach_storage(self):
        for name in ("records","_records","_cipher","_adapters","_rows","_save","put_credential","use_credential"):
            self.assertFalse(hasattr(self.notes,name))
        with self.assertRaises(AttributeError):
            self.notes.actor=B
        with self.assertRaises(private.Unavailable):
            private.notes_for(self.notes,B)
        with patch.object(self.trusted,"_cipher",side_effect=AssertionError("unexpected lookup")):
            for method,args in ((self.notes.list,()),(self.notes.count,()),(self.notes.read_note,("note",1)),
                                (self.notes.put_note,("note",1,LABEL,TEXT)),(self.notes.forget,("note",1))):
                with self.subTest(method=method.__name__),self.assertRaises(private.Unavailable):
                    method(self.db,B,*args)
        self.assertEqual(self.trusted.read_note(self.db,B,"note",1),"Other person's note.")

    def test_guessed_revision_cannot_read_replace_or_forget_a_service(self):
        for operation,args in ((self.notes.read_note,()),(self.notes.put_note,(LABEL,TEXT)),(self.notes.forget,())):
            for slot in ("login","missing"):
                with self.subTest(slot=slot,operation=operation.__name__),self.assertRaises(store.Conflict):
                    operation(self.db,A,slot,1,*args)
        with self.assertRaises(TypeError):
            self.notes.forget(self.db,A,"login",1,notes_only=False)
        adapter=private.Records(fixture.AESGCM(self.f.key),namespace="sample",
                                adapters={(A,*LOGIN):lambda value:value==OPAQUE})
        self.assertTrue(adapter.use_credential(self.db,A,"login",1,LOGIN))
        adapter.forget(self.db,A,"login",1)
        with self.assertRaises(store.Conflict):
            self.notes.put_note(self.db,A,"login",2,LABEL,TEXT)

    def test_worker_lookup_and_edit_follow_one_note_across_a_credential_change(self):
        f=self.f
        self.trusted.put_credential(self.db,A,"login",1,LABEL,LOGIN,OPAQUE)
        f.offer()
        proof=fixture.proof()
        proof.personal_scope=(f.who,f.context)
        proof.private_records=self.notes
        result=org_private_notes.lookup(self.db,f.who,"@private:label:WEEKEND PLAN",proof,NOW,f.context,records=self.notes)
        item,=result["private_notes"]
        self.assertEqual(item,dict(slot="note",label=LABEL,revision=1,text=TEXT))
        self.trusted.put_credential(self.db,A,"login",2,"Desk",LOGIN,OPAQUE)
        self.assertTrue(f.current(proof))
        self.assertEqual(f.apply(fixture.edit(item,label="Straße café",text="Sunday."),proof),"Updated the private note.")
        self.assertFalse(f.current(proof))
        rows,fresh=f.lookup("@private:label:STRASSE CAFE\u0301")
        self.assertEqual(rows,[dict(slot="note",revision=2,label="Straße café",text="Sunday.")])
        self.assertEqual(f.apply(fixture.edit(rows[0],forget=True),fresh),"Forgot the private note.")
        self.assertFalse(f.current(fresh))
        self.assertEqual(self.notes.list(self.db,A),[])
        self.assertEqual(self.trusted.count(self.db,A),1)

    def test_save_and_forget_preserve_revisions_and_retirement(self):
        self.f.offer()
        self.assertEqual(self.f.apply(dict(fixture.SAVE,label="Weekday")),"Saved the private note.")
        item,=self.f.lookup("@private:label:Weekday")[0]
        self.db.commit()
        with store.database(self.f.path,write=True) as db:
            self.assertEqual(self.notes.read_note(db,A,item["slot"],1),TEXT)
            self.notes.forget(db,A,item["slot"],1)
            with self.assertRaises(store.Conflict):
                self.notes.put_note(db,A,item["slot"],0,LABEL,TEXT)
            successor=store.retire(db,NOW+1,store.member(db,A),"New assignment.",True,owner=True)
            with self.assertRaises(ValueError):
                self.notes.list(db,A)
            with self.assertRaises(private.Unavailable):
                self.notes.list(db,successor)
            self.assertEqual(private.notes_for(self.trusted,successor).list(db,successor),[])
